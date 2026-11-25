import { afterEach, expect, it, vi } from 'vitest'
import { sendMessageStream } from './chatApi'
import { setApiSessionUser } from './sessionScope'

afterEach(() => { vi.unstubAllGlobals(); setApiSessionUser(null) })

it('only reports success after the explicit server completion marker', async () => {
  const chunk = vi.fn(), done = vi.fn(), error = vi.fn()
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('data: {"content":"partial"}\n\n')))
  await sendMessageStream('question', [], chunk, done, error)
  expect(chunk).toHaveBeenCalledWith('partial')
  expect(done).not.toHaveBeenCalled()
  expect(error).toHaveBeenCalledWith(expect.stringContaining('中断'))
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('data: {"content":"complete"}\n\ndata: [DONE]\n\n')))
  await sendMessageStream('question', [], chunk, done, error)
  expect(done).toHaveBeenCalledOnce()
})

it('forwards Stage E lifecycle and tool events without treating them as assistant text', async () => {
  const onChunk = vi.fn(), onDone = vi.fn(), onError = vi.fn()
  const toolEvents = vi.fn(), executionEvents = vi.fn()
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response([
    'id: run-1:1', 'data: {"type":"run_started","run_id":"run-1","seq":1,"event_id":"run-1:1","timestamp":"2026-11-17T00:00:00Z"}', '',
    'id: run-1:2', 'data: {"type":"tool_call_started","run_id":"run-1","seq":2,"call_id":"c","tool":"search_notes"}', '',
    'id: run-1:3', 'data: {"type":"tool_call_finished","run_id":"run-1","seq":3,"call_id":"c","tool":"search_notes","status":"ok"}', '',
    'id: run-1:4', 'data: {"type":"text_delta","run_id":"run-1","seq":4,"content":"answer"}', '',
    'id: run-1:5', 'data: {"type":"run_completed","run_id":"run-1","seq":5,"timestamp":"2026-11-17T00:00:00Z"}', '',
    'data: [DONE]', '',
  ].join('\n'))))
  const call: Parameters<typeof sendMessageStream> = ['q', [], onChunk, onDone, onError]
  call[22] = toolEvents
  call[28] = executionEvents
  await sendMessageStream(...call)
  expect(onChunk).toHaveBeenCalledExactlyOnceWith('answer')
  expect(toolEvents).toHaveBeenCalledTimes(2)
  expect(executionEvents.mock.calls.map(([event]) => event.type)).toEqual(['run_started', 'run_completed'])
  expect(onDone).toHaveBeenCalledTimes(1)
  expect(onError).not.toHaveBeenCalled()
})

it('binds the stream to its account and does not complete a cancelled stream', async () => {
  setApiSessionUser(7)
  const done = vi.fn(), error = vi.fn(), controller = new AbortController()
  const fetch = vi.fn().mockRejectedValue(new DOMException('Stopped', 'AbortError'))
  vi.stubGlobal('fetch', fetch)
  await sendMessageStream('q', [], vi.fn(), done, error, undefined, undefined, controller.signal)
  expect(fetch.mock.calls[0][1].headers['X-Mnemox-User-Id']).toBe('7')
  expect(done).not.toHaveBeenCalled()
  expect(error).toHaveBeenCalledWith(expect.stringContaining('停止'))
})

it('ignores a late response when the account changed while fetch was pending', async () => {
  setApiSessionUser(7)
  let resolveFetch!: (response: Response) => void
  vi.stubGlobal('fetch', vi.fn(() => new Promise<Response>(resolve => { resolveFetch = resolve })))
  const chunk = vi.fn(), done = vi.fn(), error = vi.fn()
  const pending = sendMessageStream('q', [], chunk, done, error)
  setApiSessionUser(8)
  resolveFetch(new Response('data: {"content":"account 7 private reply"}\n\ndata: [DONE]\n\n'))
  await pending
  expect(chunk).not.toHaveBeenCalled()
  expect(done).not.toHaveBeenCalled()
  expect(error).not.toHaveBeenCalled()
})

it('shows provider unauthorized as a model failure and application unauthorized as an expired login', async () => {
  const error = vi.fn()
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

    await sendMessageStream('q', [], vi.fn(), vi.fn(), error)
    expect(error).toHaveBeenLastCalledWith(expect.stringContaining('模型服务拒绝了 API Key 或模型权限'))
    expect(error.mock.lastCall?.[0]).not.toContain('sk-cannot-display123')
    expect(invalidated).not.toHaveBeenCalled()

    await sendMessageStream('q', [], vi.fn(), vi.fn(), error)
    expect(error).toHaveBeenLastCalledWith('登录状态已过期，请重新登录')
    expect(invalidated).toHaveBeenCalledOnce()
  } finally {
    window.removeEventListener('mnemox:session-invalidated', invalidated)
  }
})

it('keeps received chunks and classifies structured streaming failure without showing upstream text', async () => {
  const chunk = vi.fn(), done = vi.fn(), error = vi.fn()
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(
    'data: {"content":"partial"}\n\ndata: {"error":"{raw unsafe provider payload}","code":"insufficient_quota","upstream_status":429}\n\n',
  )))
  await sendMessageStream('q', [], chunk, done, error)
  expect(chunk).toHaveBeenCalledWith('partial')
  expect(done).not.toHaveBeenCalled()
  expect(error).toHaveBeenCalledWith(expect.stringContaining('模型账户余额或配额不足'))
  expect(error.mock.lastCall?.[0]).not.toContain('raw unsafe')
})
