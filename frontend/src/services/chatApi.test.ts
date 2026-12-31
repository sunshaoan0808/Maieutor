import { afterEach, expect, it, vi } from 'vitest'
import { continueExecutionFromCheckpoint, convertMessageToQuestionCard, sendMessageStream } from './chatApi'
import { setApiSessionUser } from './sessionScope'

afterEach(() => { vi.unstubAllGlobals(); setApiSessionUser(null) })

it('keeps block receipts out of prose and omits the retired teaching-demo header', async () => {
  const event = { type: 'ui_block_created', turn_id: 't', conversation_id: 4, kind: 'teaching_demo', block_id: 'd' }
  const fetch = vi.fn().mockImplementation(() => Promise.resolve(new Response(`data: ${JSON.stringify(event)}\n\ndata: [DONE]\n\n`)))
  vi.stubGlobal('fetch', fetch)
  const callbacks = { onChunk: vi.fn(), onDone: vi.fn(), onError: vi.fn(), onUiBlockCreated: vi.fn() }
  await sendMessageStream({ message: '演示一下', conversationId: 4, callbacks })
  expect(new Headers(fetch.mock.calls[0][1].headers).has('X-Mnemox-Teaching-Demo')).toBe(false)
  expect(callbacks.onUiBlockCreated).toHaveBeenCalledWith(event)
  expect(callbacks.onChunk).not.toHaveBeenCalled()
})

it('sends the reader action and handles committed artifacts separately from visible text and tool steps', async () => {
  const fetch = vi.fn().mockResolvedValueOnce(new Response([
    'data: {"type":"action_progress","message":"正在梳理","content":"not prose"}',
    'data: {"type":"action_result","tool":"present_mindmap","status":"not_delivered"}',
    'data: {"type":"ui_block_created","turn_id":"t","conversation_id":4,"kind":"mindmap","block_id":"b"}',
    'data: {"type":"question_card_available","turn_id":"t","conversation_id":4,"message_id":6}',
    'data: {"type":"roadmap_draft_ready","turn_id":"t","preview_path":"/roadmap?goal_id=2&draft=3"}',
    'data: [DONE]',
  ].join('\r\n\r\n'))).mockResolvedValueOnce(new Response('data: [DONE]'))
  vi.stubGlobal('fetch', fetch)
  const callbacks = {
    onChunk: vi.fn(), onDone: vi.fn(), onError: vi.fn(), onToolProcess: vi.fn(), onActionProgress: vi.fn(),
    onUiBlockCreated: vi.fn(), onQuestionCardAvailable: vi.fn(), onRoadmapDraftReady: vi.fn(),
    onActionResult: vi.fn(),
  }
  await sendMessageStream({ message: '为《向量》整理核心知识思维导图', conversationId: 4, materialIds: [8], action: 'mindmap', callbacks })
  const request = JSON.parse(fetch.mock.calls[0][1].body)
  expect(request).toMatchObject({ action: 'mindmap', material_ids: [8], message: '为《向量》整理核心知识思维导图' })
  expect(request).not.toHaveProperty('skill_id')
  expect(callbacks.onActionProgress).toHaveBeenCalledWith('正在梳理')
  expect(callbacks.onActionResult).toHaveBeenCalledWith({ tool: 'present_mindmap', status: 'not_delivered' })
  expect(callbacks.onUiBlockCreated).toHaveBeenCalledWith(expect.objectContaining({ conversation_id: 4, turn_id: 't', block_id: 'b', kind: 'mindmap' }))
  expect(callbacks.onQuestionCardAvailable).toHaveBeenCalledWith(expect.objectContaining({ message_id: 6 }))
  expect(callbacks.onRoadmapDraftReady).toHaveBeenCalledWith(expect.objectContaining({ preview_path: '/roadmap?goal_id=2&draft=3' }))
  expect(callbacks.onDone).toHaveBeenCalledOnce()
  expect(callbacks.onToolProcess).not.toHaveBeenCalled()
  expect(callbacks.onChunk).not.toHaveBeenCalled()
  await sendMessageStream({ message: '向量', skillId: 'quiz', callbacks })
  expect(JSON.parse(fetch.mock.calls[1][1].body)).toMatchObject({ message: '向量', skill_id: 'quiz' })
  expect(JSON.parse(fetch.mock.calls[1][1].body)).not.toHaveProperty('action')
})

it('asks to convert the saved message without resending text or model parameters', async () => {
  const receipt = { status: 'presented', block_id: 'b' }
  const fetch = vi.fn().mockResolvedValue(Response.json(receipt))
  vi.stubGlobal('fetch', fetch)
  await expect(convertMessageToQuestionCard(6)).resolves.toEqual(receipt)
  expect(fetch).toHaveBeenCalledExactlyOnceWith('/api/chat/messages/6/question-card', expect.objectContaining({ method: 'POST' }))
  expect(fetch.mock.calls[0][1].body).toBeUndefined()
})

it('only reports success after the explicit server completion marker', async () => {
  const onChunk = vi.fn(), onDone = vi.fn(), onError = vi.fn()
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('data: {"content":"partial"}\n\n')))
  await sendMessageStream({ message: 'question', callbacks: { onChunk, onDone, onError } })
  expect(onChunk).toHaveBeenCalledWith('partial')
  expect(onDone).not.toHaveBeenCalled()
  expect(onError).toHaveBeenCalledWith(expect.stringContaining('中断'))
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('data: {"content":"complete"}\n\ndata: [DONE]\n\n')))
  await sendMessageStream({ message: 'question', callbacks: { onChunk, onDone, onError } })
  expect(onDone).toHaveBeenCalledOnce()
})

it('forwards Stage E lifecycle and tool events without treating them as assistant text', async () => {
  const onChunk = vi.fn(), onDone = vi.fn(), onError = vi.fn()
  const onToolProcess = vi.fn(), onExecutionEvent = vi.fn()
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response([
    'id: run-1:1', 'data: {"type":"run_started","run_id":"run-1","seq":1,"event_id":"run-1:1","timestamp":"2026-11-17T00:00:00Z"}', '',
    'id: run-1:2', 'data: {"type":"tool_call_started","run_id":"run-1","seq":2,"call_id":"c","tool":"search_notes"}', '',
    'id: run-1:3', 'data: {"type":"tool_call_finished","run_id":"run-1","seq":3,"call_id":"c","tool":"search_notes","status":"ok"}', '',
    'id: run-1:4', 'data: {"type":"text_delta","run_id":"run-1","seq":4,"content":"answer"}', '',
    'id: run-1:5', 'data: {"type":"run_completed","run_id":"run-1","seq":5,"timestamp":"2026-11-17T00:00:00Z"}', '',
    'data: [DONE]', '',
  ].join('\n'))))
  await sendMessageStream({
    message: 'q',
    callbacks: { onChunk, onDone, onError, onToolProcess, onExecutionEvent },
  })
  expect(onChunk).toHaveBeenCalledExactlyOnceWith('answer')
  expect(onToolProcess).toHaveBeenCalledTimes(2)
  expect(onExecutionEvent.mock.calls.map(([event]) => event.type)).toEqual(['run_started', 'run_completed'])
  expect(onDone).toHaveBeenCalledTimes(1)
  expect(onError).not.toHaveBeenCalled()
})

it('binds the stream to its account and does not complete a cancelled stream', async () => {
  setApiSessionUser(7)
  const onDone = vi.fn(), onError = vi.fn(), controller = new AbortController()
  const fetch = vi.fn().mockRejectedValue(new DOMException('Stopped', 'AbortError'))
  vi.stubGlobal('fetch', fetch)
  await sendMessageStream({
    message: 'q',
    signal: controller.signal,
    callbacks: { onChunk: vi.fn(), onDone, onError },
  })
  expect(fetch.mock.calls[0][1].headers['X-Mnemox-User-Id']).toBe('7')
  expect(onDone).not.toHaveBeenCalled()
  expect(onError).toHaveBeenCalledWith(expect.stringContaining('停止'))
})

it('ignores a late response when the account changed while fetch was pending', async () => {
  setApiSessionUser(7)
  let resolveFetch!: (response: Response) => void
  vi.stubGlobal('fetch', vi.fn(() => new Promise<Response>(resolve => { resolveFetch = resolve })))
  const onChunk = vi.fn(), onDone = vi.fn(), onError = vi.fn()
  const pending = sendMessageStream({ message: 'q', callbacks: { onChunk, onDone, onError } })
  setApiSessionUser(8)
  resolveFetch(new Response('data: {"content":"account 7 private reply"}\n\ndata: [DONE]\n\n'))
  await pending
  expect(onChunk).not.toHaveBeenCalled()
  expect(onDone).not.toHaveBeenCalled()
  expect(onError).not.toHaveBeenCalled()
})

it('shows provider unauthorized as a model failure and application unauthorized as an expired login', async () => {
  const onError = vi.fn()
  setApiSessionUser(7)
  const invalidated = vi.fn()
  window.addEventListener('mnemox:session-invalidated', invalidated)
  try {
    const fetch = vi.fn().mockResolvedValueOnce(Response.json({
      detail: { code: 'invalid_api_key', upstream_status: 401, message: 'Raw provider key sk-cannot-display123' },
    }, { status: 401 })).mockResolvedValueOnce(Response.json({
      detail: '未提供访问令牌',
    }, { status: 401 }))
    vi.stubGlobal('fetch', fetch)

    await sendMessageStream({ message: 'q', callbacks: { onChunk: vi.fn(), onDone: vi.fn(), onError } })
    expect(onError).toHaveBeenLastCalledWith(expect.stringContaining('模型服务拒绝了 API Key 或模型权限'))
    expect(onError.mock.lastCall?.[0]).not.toContain('sk-cannot-display123')
    expect(invalidated).not.toHaveBeenCalled()

    await sendMessageStream({ message: 'q', callbacks: { onChunk: vi.fn(), onDone: vi.fn(), onError } })
    expect(onError).toHaveBeenLastCalledWith('登录状态已过期，请重新登录')
    expect(invalidated).toHaveBeenCalledOnce()
  } finally {
    window.removeEventListener('mnemox:session-invalidated', invalidated)
  }
})

it('keeps received chunks and classifies structured streaming failure without showing upstream text', async () => {
  const onChunk = vi.fn(), onDone = vi.fn(), onError = vi.fn()
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(
    'data: {"content":"partial"}\n\ndata: {"error":"{raw unsafe provider payload}","code":"insufficient_quota","upstream_status":429}\n\n',
  )))
  await sendMessageStream({ message: 'q', callbacks: { onChunk, onDone, onError } })
  expect(onChunk).toHaveBeenCalledWith('partial')
  expect(onDone).not.toHaveBeenCalled()
  expect(onError).toHaveBeenCalledWith(expect.stringContaining('模型账户余额或配额不足'))
  expect(onError.mock.lastCall?.[0]).not.toContain('raw unsafe')
})

it('serializes web_search_enabled for undefined, false, and true values', async () => {
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(new Response('data: [DONE]\n\n'))
    .mockResolvedValueOnce(new Response('data: [DONE]\n\n'))
    .mockResolvedValueOnce(new Response('data: [DONE]\n\n'))
  vi.stubGlobal('fetch', fetchMock)

  await sendMessageStream({
    message: 'q-default',
    webSearchMode: 'auto',
    webSearchProviderName: 'exa',
    callbacks: { onChunk: vi.fn(), onDone: vi.fn(), onError: vi.fn() },
  })
  const defaultPayload = JSON.parse(fetchMock.mock.calls[0][1].body)
  expect('web_search_enabled' in defaultPayload).toBe(false)
  expect(defaultPayload.web_search_mode).toBeUndefined()
  expect(defaultPayload.web_search_provider_name).toBeUndefined()

  await sendMessageStream({
    message: 'q-local',
    webSearchEnabled: false,
    webSearchMode: 'auto',
    webSearchProviderName: 'exa',
    callbacks: { onChunk: vi.fn(), onDone: vi.fn(), onError: vi.fn() },
  })
  const disabledPayload = JSON.parse(fetchMock.mock.calls[1][1].body)
  expect(disabledPayload.web_search_enabled).toBe(false)
  expect(disabledPayload.web_search_mode).toBeUndefined()
  expect(disabledPayload.web_search_provider_name).toBeUndefined()

  await sendMessageStream({
    message: 'q-web',
    webSearchEnabled: true,
    webSearchMode: 'auto',
    webSearchProviderName: 'exa',
    reasoningEffort: 'high',
    callbacks: { onChunk: vi.fn(), onDone: vi.fn(), onError: vi.fn() },
  })
  const enabledPayload = JSON.parse(fetchMock.mock.calls[2][1].body)
  expect(enabledPayload.web_search_enabled).toBe(true)
  expect(enabledPayload.web_search_mode).toBe('auto')
  expect(enabledPayload.web_search_provider_name).toBe('exa')
  expect(enabledPayload.reasoning_effort).toBe('high')
})

it('resumes from checkpoint via named params without triggering onTurnId', async () => {
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(new Response([
      'data: {"type":"run_started","run_id":"run-2","seq":1,"event_id":"run-2:1","timestamp":"2026-11-17T00:00:00Z"}',
      '',
      'data: {"content":"resumed answer"}',
      '',
      'data: [DONE]',
      '',
    ].join('\n')))
    .mockResolvedValueOnce(new Response('data: [DONE]\n\n'))
  vi.stubGlobal('fetch', fetchMock)

  const onChunk = vi.fn(), onDone = vi.fn(), onError = vi.fn(), onExecutionEvent = vi.fn()
  await continueExecutionFromCheckpoint('turn/source-1', 42, onChunk, onDone, onError, onExecutionEvent)

  expect(fetchMock.mock.calls[0][0]).toBe('/api/chat/executions/turn%2Fsource-1/resume')
  expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual({
    conversation_id: 42,
    confirm_new_model_call: true,
  })
  expect(onChunk).toHaveBeenCalledExactlyOnceWith('resumed answer')
  expect(onExecutionEvent.mock.calls.map(([event]) => event.type)).toEqual(['run_started'])
  expect(onDone).toHaveBeenCalledOnce()
  expect(onError).not.toHaveBeenCalled()

  const onTurnId = vi.fn()
  await sendMessageStream({
    message: '',
    conversationId: 42,
    resumeSourceTurnId: 'turn-source-2',
    callbacks: { onChunk: vi.fn(), onDone: vi.fn(), onError: vi.fn(), onTurnId },
  })
  expect(onTurnId).not.toHaveBeenCalled()
})

it('flushes final SSE frames without a trailing newline and accepts data: without a space', async () => {
  const onChunk = vi.fn(), onDone = vi.fn(), onError = vi.fn()
  const encoder = new TextEncoder()
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      controller.enqueue(encoder.encode('data:{"content":"hello "}\n'))
      controller.enqueue(encoder.encode('data:{"content":"world"}\ndata:[DONE]'))
      controller.close()
    },
  })
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(stream)))

  await sendMessageStream({ message: 'question', callbacks: { onChunk, onDone, onError } })

  expect(onChunk.mock.calls.map(([part]) => part)).toEqual(['hello ', 'world'])
  expect(onDone).toHaveBeenCalledOnce()
  expect(onError).not.toHaveBeenCalled()
})

it('warns on unparseable non-empty SSE JSON frames without dropping valid frames', async () => {
  const warn = vi.spyOn(console, 'warn').mockImplementation(() => {})
  const onChunk = vi.fn(), onDone = vi.fn(), onError = vi.fn()
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(
    'data: {broken json\n\ndata:{"content":"ok"}\n\ndata: [DONE]',
  )))

  try {
    await sendMessageStream({ message: 'question', callbacks: { onChunk, onDone, onError } })
    expect(warn).toHaveBeenCalledOnce()
    expect(onChunk).toHaveBeenCalledExactlyOnceWith('ok')
    expect(onDone).toHaveBeenCalledOnce()
    expect(onError).not.toHaveBeenCalled()
  } finally {
    warn.mockRestore()
  }
})

it('emits structured provider/model metadata through onErrorDetail without breaking single-arg onError', async () => {
  const onError = vi.fn(), onErrorDetail = vi.fn()
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(
    'data: {"error":"AI 回复失败","code":"model_not_found","upstream_status":404,"provider_name":"xyleisure","model":"gemini-4-neon-xhigh"}\n\n',
  )))
  await sendMessageStream({
    message: 'hello',
    callbacks: { onChunk: vi.fn(), onDone: vi.fn(), onError, onErrorDetail },
  })
  expect(onError).toHaveBeenCalledExactlyOnceWith(expect.stringContaining('当前模型不可用'))
  expect(onErrorDetail).toHaveBeenCalledExactlyOnceWith({
    code: 'model_not_found',
    upstreamStatus: 404,
    providerName: 'xyleisure',
    model: 'gemini-4-neon-xhigh',
  })
})

it('forwards server turn_metrics elapsed_ms before done so mobile lock-screen sleep does not inflate work duration', async () => {
  const onChunk = vi.fn(), onDone = vi.fn(), onError = vi.fn(), onTurnMetrics = vi.fn()
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(
    'data: {"content":"done"}\n\ndata: {"type":"turn_metrics","elapsed_ms":159700}\n\ndata: [DONE]\n\n',
  )))
  await sendMessageStream({
    message: 'plan',
    callbacks: { onChunk, onDone, onError, onTurnMetrics },
  })
  expect(onTurnMetrics).toHaveBeenCalledExactlyOnceWith({ elapsed_ms: 159700 })
  expect(onDone).toHaveBeenCalledOnce()
  expect(onError).not.toHaveBeenCalled()
})
