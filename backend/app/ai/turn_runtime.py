"""Owner-scoped, protocol-neutral streaming tool loop for coach chats.

This module intentionally does not mutate knowledge: all exposed tools are read
operations. S6 adds persisted, user-confirmed write drafts.
"""
from __future__ import annotations

import asyncio
import json
import time
from copy import deepcopy
from dataclasses import replace
from collections import defaultdict
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

from app.ai.codecs.base import AssistantTurn, NormalizedEvent, ToolCallAssembler
from app.ai.protocols import CHAT_COMPLETIONS, MESSAGES, RESPONSES
from app.services.context_builder import estimate_tokens
from app.services.coach_chat_store import estimate_wire_messages
from app.ai.model_profile import compute_budget
from app.services.tool_registry import COACH_READ_TOOLS, ToolSpec, coach_tool_schema
from app.utils.prompt_safety import wrap_untrusted_context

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
TOOL_STAGE_SECONDS = 300
MAX_CONCURRENT_TOOLS = 4
MAX_RESULT_CHARS = 8000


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
        if protocol == CHAT_COMPLETIONS and msg.get('role') == 'tool':
            refs.append((idx, None))
        elif protocol == RESPONSES and msg.get('type') == 'function_call_output':
            refs.append((idx, None))
        elif protocol == MESSAGES and msg.get('role') == 'user' and isinstance(msg.get('content'), list):
            for block_ix, block in enumerate(msg['content']):
                if isinstance(block, dict) and block.get('type') == 'tool_result':
                    refs.append((idx, block_ix))
    changed = 0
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
                        thinking[idx]['thinking'] = thinking[idx].get('thinking', '') + delta.get('thinking', '')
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
        async for event in _messages_http_stream(provider, body, codec):
            yield event
    else:
        async for event in codec.stream(provider.client, body):
            yield event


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


def _digest_result(name: str, value: Any) -> str:
    """A factual, bounded receipt that is useful without another tool call."""
    labels = {
        'search_wrong_questions': '错题', 'search_notes': '笔记',
        'search_materials': '学习资料', 'search_memories': '记忆',
        'search_conversations': '历史对话', 'get_review_queue': '复习项',
        'search_concepts': '概念', 'get_study_stats': '学习统计',
        'web_search': '网页', 'read_material': '资料内容',
    }
    label = labels.get(name, name)
    if not isinstance(value, dict):
        return f'{label}：返回完成'
    if value.get('error'):
        return f'{label}：查询失败'
    if name == 'remember':
        return f'记忆：{value.get("status", "待确认")} · {str(value.get("value", ""))[:110]}'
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
        return f'{label} {len(hits)} 条：' + ('；'.join(parts) if parts else '无可展示要点')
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


async def run_turn(
    *,
    provider,
    messages: list[dict],
    system_prompt: str,
    user_id: int,
    execute: ToolExecutor,
    enabled_tools: dict[str, ToolSpec] | None = None,
    max_rounds: int = MAX_ROUNDS,
    tool_stage_seconds: float = TOOL_STAGE_SECONDS,
    heartbeat_interval: float = 15.0,
    stream_transport=None,
    records: list[dict] | None = None,
    on_tool_receipt: Callable[[dict], Awaitable[None]] | None = None,
) -> AsyncIterator[str | dict]:
    """Emit text chunks + typed UI events; no tool directly writes user records.

    stream_transport is injectable for deterministic strict-server contract tests.
    """
    if user_id <= 0:
        raise ValueError('authenticated user required')
    codec = getattr(provider, 'codec', None)
    if codec is None or codec.protocol not in (MESSAGES, RESPONSES, CHAT_COMPLETIONS):
        raise ValueError('tool codec unavailable')
    profile = provider.model_profile
    max_rounds = min(MAX_ROUNDS, max(1, int(max_rounds)))
    tool_specs = dict(COACH_READ_TOOLS if enabled_tools is None else enabled_tools)
    history = _wire_messages(codec.protocol, messages, system_prompt)
    cache: dict[str, tuple[str, str, list[dict]]] = {}
    inflight: dict[str, asyncio.Task] = {}
    failures: dict[str, int] = defaultdict(int)
    failed: set[str] = set()
    records = records if records is not None else []
    started = time.monotonic()
    stop_reason: str | None = None
    round_count = 0

    async def call_tool(call: dict, round_number: int, index: int, sem: asyncio.Semaphore) -> dict:
        name, call_id = call['name'], call['id']
        spec = tool_specs.get(name)
        begin = time.monotonic()
        status = 'ok'
        args = call.get('arguments')
        try:
            if spec is None:
                raise ValueError('unsupported_tool')
            if name in failed:
                raise ValueError('tool_disabled_after_repeated_errors')
            validated = spec.validate(args, user_id=user_id)
            key = json.dumps([name, validated], ensure_ascii=False, sort_keys=True)
            if key in cache:
                content, digest, cached_sources = cache[key]
                status = 'cached'
                value = None
            else:
                remaining = tool_stage_seconds - (time.monotonic() - started)
                if remaining <= 0:
                    raise asyncio.TimeoutError()
                if key in inflight:
                    value = await inflight[key]
                    status = 'cached'
                else:
                    async def bounded_read():
                        async with sem:
                            async def dispatch():
                                if spec.kind in {'write_draft', 'roadmap_draft'}:
                                    return await execute(name, validated, call_id=call_id)
                                return await execute(name, validated)
                            return await asyncio.wait_for(
                                dispatch(), timeout=min(remaining, spec.timeout_seconds))
                    task = asyncio.create_task(bounded_read())
                    inflight[key] = task
                    try:
                        value = await task
                    finally:
                        inflight.pop(key, None)
                content = wrap_untrusted_context(
                    f'工具 {name} 的查询结果',
                    _truncate_result(value, min(spec.result_cap, 32000)),
                    source=f'coach_tool:{name}')
                digest = _digest_result(name, value)
                cached_sources = _sources(value)
                cache[key] = (content, digest, cached_sources)
            if status == 'ok':
                failures[name] = 0
        except Exception as exc:
            status = 'error'
            value = None
            # Return a safe error class, never secrets or raw upstream exceptions.
            content = json.dumps({'error': type(exc).__name__,
                                  'message': '工具不可用或参数无效，请检查参数后重试'},
                                 ensure_ascii=False)
            failures[name] += 1
            if failures[name] >= 3:
                failed.add(name)
        record = {'call_id': call_id, 'round': round_number, 'call_index': index,
                  'tool_name': name, 'args': args if isinstance(args, dict) else {},
                  'status': status, 'result_text': content[:32000],
                  'result_digest': digest if status != 'error' else f'{name}: 查询失败',
                  'sources': cached_sources if status != 'error' else [], 'duration_ms': int((time.monotonic() - begin) * 1000)}
        draft = value if spec and spec.kind == 'write_draft' and isinstance(value, dict) else None
        memory_event = value if spec and spec.kind == 'memory_direct' and isinstance(value, dict) else None
        if draft and draft.get('id'):
            record['draft_id'] = draft['id']
        return {'id': call_id, 'name': name, 'content': content, 'record': record,
                'draft': draft if status == 'ok' else None,
                'memory_event': memory_event if status == 'ok' else None}

    while True:
        round_count += 1
        time_limit = time.monotonic() - started >= tool_stage_seconds
        exhausted = round_count > max_rounds
        if time_limit or exhausted:
            stop_reason = 'time_budget' if time_limit else 'max_rounds'
        available = {name: spec for name, spec in tool_specs.items() if name not in failed}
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
            prompt += '\n查询已达上限，请基于已有结果回答，并说明还缺什么。'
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
                      base_url=getattr(provider, 'base_url', '') or '')
        if codec.protocol == MESSAGES:
            kwargs['system_prompt'] = prompt
        body = codec.build_request(**kwargs)
        text_parts: list[str] = []
        calls: list[dict] = []
        opaque: list[dict] = []
        retry_used = False
        while True:
            emitted = False
            transport = (stream_transport(provider, codec, body) if stream_transport
                         else provider_events(provider, codec, body))
            try:
                async for event in transport:
                    # Never repeat an attempted stream after receiving *any*
                    # event (even signed thinking or usage, not just visible text).
                    emitted = True
                    if event.type == 'TextDelta':
                        piece = event.data.get('text', '')
                        if piece:
                            text_parts.append(piece)
                            yield piece
                    elif event.type == 'ToolCallDone':
                        data = event.data
                        if data.get('id') and data.get('name'):
                            calls.append({'id': str(data['id']), 'name': str(data['name']),
                                          'arguments': data.get('arguments') or {}})
                    elif event.type == 'Opaque':
                        opaque.append(event.data)
                    elif event.type == 'Usage':
                        usage = event.data
                        if hasattr(provider, 'record_last_usage'):
                            provider.record_last_usage(input_tokens=usage.get('input_tokens'),
                                                       output_tokens=usage.get('output_tokens'))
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
                base_url = getattr(provider, 'base_url', '') or ''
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
                        if read_name not in COACH_READ_TOOLS:
                            continue
                        try:
                            argument = COACH_READ_TOOLS[read_name].validate(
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
                    body = codec.build_request(**kwargs)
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
                            body = codec.build_request(**kwargs)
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
        if not calls or stop_reason:
            break
        history.extend(codec.replay_assistant(
            _assistant_turn(codec.protocol, provider.model, ''.join(text_parts), calls, opaque),
            model=provider.model))
        sem = asyncio.Semaphore(MAX_CONCURRENT_TOOLS)
        for call in calls:
            yield {'type': 'tool_call_started', 'call_id': call['id'], 'tool': call['name'],
                   'label': tool_specs.get(call['name'], ToolSpec(
                       call['name'], '', COACH_READ_TOOLS['web_search'].arguments)).label or call['name'],
                   'preview': str(call.get('arguments', {}).get('query') or '')[:160],
                   'round': round_count}
        # Read-only tools can execute concurrently but use separate DB sessions
        # in the caller-supplied executor, never share an AsyncSession.
        batch = asyncio.gather(*(
            call_tool(call, round_count, idx, sem) for idx, call in enumerate(calls)))
        try:
            while not batch.done():
                try:
                    await asyncio.wait_for(asyncio.shield(batch), timeout=max(0.01, heartbeat_interval))
                except asyncio.TimeoutError:
                    yield {'type': 'heartbeat'}
            responses = batch.result()
        finally:
            if not batch.done():
                batch.cancel()
        for response in responses:
            record = response.pop('record')
            draft = response.pop('draft', None)
            memory_event = response.pop('memory_event', None)
            # The receipt is durable BEFORE any success event reaches the
            # browser or a subsequent model round starts. Process crashes can
            # resume using completed receipts without rerunning writes.
            if on_tool_receipt is not None:
                await on_tool_receipt(record)
            records.append(record)
            yield {'type': 'tool_call_finished',
                   'call_id': record['call_id'], 'tool': record['tool_name'],
                   'status': record['status'], 'summary': record['result_digest'],
                   'sources': record['sources'], 'duration_ms': record['duration_ms']}
            if draft and draft.get('id'):
                yield {'type': 'draft_created', 'draft': draft}
            if memory_event and memory_event.get('status') in ('auto_remembered', 'needs_confirmation'):
                yield {'type': 'memory_created', 'memory': memory_event}
        history.extend(codec.tool_results(responses))
